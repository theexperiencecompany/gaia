/**
 * Deterministic fixtures for the routes the shared visual-parity gate cannot
 * reach: /mail, /payment/success, /profile/[id] and the members, voices and
 * experimental settings sections. Every value here is fixed; nothing reads a
 * live Gmail account, a Dodo checkout or an ElevenLabs catalog.
 *
 * Used by scripts/effect-ui/visual-parity-fixtures.mjs.
 */
import { execFile } from "node:child_process";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

/**
 * A dedicated public-card owner, separate from the shared dev user, so a
 * concurrent e2e reset cannot delete the card mid-capture.
 */
export const PROFILE_USER = "effect-ui-profile@gaia.local";

export const API_PORT = process.env.API_PORT ?? "8000";
export const API = `http://localhost:${API_PORT}/api/v1`;

/** The clock both mail captures run on. Fixed so "2h ago" and the day groups match. */
export const MAIL_NOW = "2026-12-01T15:30:00.000Z";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

const at = (offsetMs) => new Date(Date.parse(MAIL_NOW) + offsetMs).toISOString();

const htmlBody = (text) =>
  Buffer.from(
    `<div style="font-family:Arial,Helvetica,sans-serif;color:#111"><p>${text}</p><p>Thanks,<br />The team</p></div>`,
  ).toString("base64");

const mailPayload = (text) => ({
  parts: [{ mimeType: "text/html", body: { data: htmlBody(text) } }],
  body: { data: htmlBody(text) },
});

const mail = (spec) => ({
  id: spec.id,
  from: spec.from,
  subject: spec.subject,
  time: at(spec.offset),
  snippet: spec.snippet,
  labelIds: ["INBOX", ...(spec.labels ?? [])],
  threadId: spec.threadId ?? `thread-${spec.id}`,
  payload: mailPayload(spec.snippet),
});

/** Page one: 20 rows, five day groups, mixed unread and starred. */
export const MAIL_PAGE_1 = [
  { id: "fixture-01", from: "Sarah Chen <sarah@example.com>", subject: "Q4 planning notes", offset: -5 * MINUTE, snippet: "Here are the notes from our planning session, with owners and dates.", labels: ["UNREAD"], threadId: "thread-planning" },
  { id: "fixture-02", from: "Alex Rivera <alex@example.com>", subject: "Re: Design review feedback", offset: -2 * HOUR, snippet: "I folded in the feedback on the settings shell and re-exported the frames.", labels: ["UNREAD"] },
  { id: "fixture-03", from: "GitHub <notifications@github.com>", subject: "Pull request #482 merged", offset: -4 * HOUR, snippet: "Your pull request was merged into main.", labels: ["STARRED"] },
  { id: "fixture-04", from: "Priya Patel <priya@example.com>", subject: "Lunch tomorrow?", offset: -6 * HOUR, snippet: "Are you free around noon? There is a new place on 5th." },
  { id: "fixture-05", from: "Maya Okafor <maya@example.com>", subject: "Contract renewal details", offset: -9 * HOUR, snippet: "Attaching the renewal summary for your review.", labels: ["UNREAD"] },
  { id: "fixture-06", from: "GAIA <hello@heygaia.io>", subject: "Your weekly briefing", offset: -1 * DAY - 2 * HOUR, snippet: "Three meetings, two deadlines and a draft reply waiting for you.", labels: ["UNREAD"] },
  { id: "fixture-07", from: "Linear <updates@linear.app>", subject: "Cycle 42 wrap-up", offset: -3 * DAY, snippet: "14 issues shipped, 3 carried over to the next cycle." },
  { id: "fixture-08", from: "Notion <team@notion.so>", subject: "What's new in Notion", offset: -5 * DAY, snippet: "A roundup of the latest product updates." },
  { id: "fixture-09", from: "Stripe <receipts@stripe.com>", subject: "Your invoice is ready", offset: -10 * DAY, snippet: "Invoice #0042 for November is available in your dashboard." },
  { id: "fixture-10", from: "Figma <notifications@figma.com>", subject: "Ava commented on Dashboard v3", offset: -12 * DAY, snippet: "Can we tighten the spacing on the stat row?" },
  { id: "fixture-11", from: "Vercel <notifications@vercel.com>", subject: "Production deployment succeeded", offset: -14 * DAY, snippet: "gaia-web was deployed to production in 51s." },
  { id: "fixture-12", from: "Ava Thompson <ava@example.com>", subject: "Notes from the customer call", offset: -18 * DAY, snippet: "They want a single view of all their inboxes." },
  { id: "fixture-13", from: "Sentry <alerts@sentry.io>", subject: "New issue in settings-voice", offset: -21 * DAY, snippet: "TypeError: Cannot read properties of undefined." },
  { id: "fixture-14", from: "GitHub <notifications@github.com>", subject: "Review requested on #475", offset: -24 * DAY, snippet: "Sam requested your review on the mail reader." },
  { id: "fixture-15", from: "Calendly <notifications@calendly.com>", subject: "New meeting booked", offset: -26 * DAY, snippet: "Jordan booked a 30 minute intro call." },
  { id: "fixture-16", from: "Dodo Payments <billing@dodopayments.com>", subject: "Your receipt from GAIA", offset: -40 * DAY, snippet: "Thanks for your payment. Your receipt is attached." },
  { id: "fixture-17", from: "Sam Lee <sam@example.com>", subject: "Thoughts on the launch plan", offset: -44 * DAY, snippet: "Short version: ship the reader first." },
  { id: "fixture-18", from: "Cloudflare <noreply@cloudflare.com>", subject: "Weekly security digest", offset: -48 * DAY, snippet: "No critical events this week." },
  { id: "fixture-19", from: "Ava Thompson <ava@example.com>", subject: "Re: Pricing page copy", offset: -55 * DAY, snippet: "The new headline reads much better." },
  { id: "fixture-20", from: "Raycast <hello@raycast.com>", subject: "Your December recap", offset: -60 * DAY, snippet: "You saved 3 hours with 42 commands." },
].map(mail);

/** Page two, reached by scrolling page one to the end. */
export const MAIL_PAGE_2 = [
  { id: "fixture-21", from: "GitHub <notifications@github.com>", subject: "Issue #318 closed", offset: -70 * DAY, snippet: "The issue was closed as completed." },
  { id: "fixture-22", from: "Loom <team@loom.com>", subject: "Your video is ready", offset: -75 * DAY, snippet: "The recording is ready to share." },
  { id: "fixture-23", from: "Alex Rivera <alex@example.com>", subject: "Archive: brand exploration", offset: -82 * DAY, snippet: "Old explorations, keeping them for reference." },
  { id: "fixture-24", from: "Obsidian <support@obsidian.md>", subject: "Sync is back up", offset: -90 * DAY, snippet: "All devices have caught up." },
  { id: "fixture-25", from: "GAIA <hello@heygaia.io>", subject: "Welcome to GAIA", offset: -100 * DAY, snippet: "Here is how to get the most out of your assistant." },
].map(mail);

export const MAIL_THREADS = {
  "thread-planning": [MAIL_PAGE_1[0]],
  "thread-fixture-02": [MAIL_PAGE_1[1]],
};

export const MAIL_FIRST_PAGE = {
  messages: MAIL_PAGE_1,
  nextPageToken: "fixture-page-2",
};

export const MAIL_SECOND_PAGE = {
  messages: MAIL_PAGE_2,
};

export const PAYMENT_PLAN = {
  id: "fixture-plan-pro",
  dodo_product_id: "pdt_fixture_pro",
  name: "Pro",
  plan_type: "pro",
  description: "Everything GAIA does, in one plan.",
  amount: 3000,
  currency: "USD",
  duration: "monthly",
  max_users: 1,
  features: [],
  is_active: true,
  created_at: "2026-01-01T00:00:00.000Z",
  updated_at: "2026-01-01T00:00:00.000Z",
};

export const PAYMENT_USER = {
  message: "User retrieved successfully",
  user_id: "6b0ca0000000000000000001",
  email: "effect-ui@gaia.local",
  name: "Dev User",
  picture: "",
  onboarding: { completed: true, phase: "completed" },
  created_at: "2026-01-01T00:00:00.000Z",
  updated_at: "2026-01-01T00:00:00.000Z",
};

export const PAYMENT_SUBSCRIPTION = {
  user_id: "6b0ca0000000000000000001",
  current_plan: null,
  subscription: {
    id: "fixture-subscription",
    dodo_subscription_id: "sub_fixture_0001",
    user_id: "6b0ca0000000000000000001",
    product_id: "pdt_fixture_pro",
    status: "active",
    quantity: 1,
    currency: "USD",
    payment_frequency_interval: "monthly",
    recurring_pre_tax_amount: 3000,
    cancel_at_next_billing_date: false,
    next_billing_date: "2027-12-01T00:00:00.000Z",
    previous_billing_date: "2026-12-01T00:00:00.000Z",
    cancelled_at: null,
    last_event_at: "2026-12-01T00:00:00.000Z",
    created_at: "2026-12-01T00:00:00.000Z",
    updated_at: "2026-12-01T00:00:00.000Z",
  },
  is_subscribed: true,
  days_remaining: 365,
  can_upgrade: true,
  can_downgrade: true,
  has_ever_subscribed: true,
  has_subscription: true,
  plan_type: "pro",
  status: "active",
};

export const MEMBERS_OVERVIEW = {
  members: [
    {
      user_id: "fixture-admin",
      email: "avery@fixture.test",
      name: "Avery Admin",
      role: "admin",
      created_at: "2026-01-15T10:00:00.000Z",
    },
    {
      user_id: "fixture-member-1",
      email: "max@fixture.test",
      name: "Max Member",
      role: "member",
      created_at: "2026-03-02T10:00:00.000Z",
    },
    {
      user_id: "fixture-member-2",
      email: "jordan@fixture.test",
      name: "Jordan Lee",
      role: "member",
      created_at: "2026-06-18T10:00:00.000Z",
    },
  ],
  invites: [
    {
      id: "fixture-invite-1",
      created_at: "2026-11-25T09:00:00.000Z",
      expires_at: "2026-12-02T09:00:00.000Z",
    },
  ],
  registration_policy: "invite_only",
};

export const VOICES = {
  selected_voice_id: "voice-jessica",
  voices: [
    {
      voice_id: "voice-jessica",
      name: "Jessica",
      language: "English",
      accent: "American",
      country_code: "US",
      gender: "Female",
      description: "Expressive and playful, conversational",
      preview_url: null,
      source: "account",
      languages: ["English"],
      starred: true,
    },
    {
      voice_id: "voice-rachel",
      name: "Rachel",
      language: "English",
      accent: "American",
      country_code: "US",
      gender: "Female",
      description: "Calm and composed, a steady narrator",
      preview_url: null,
      source: "account",
      languages: ["English"],
      starred: false,
    },
    {
      voice_id: "voice-alfred",
      name: "Alfred",
      language: "English",
      accent: "British",
      country_code: "GB",
      gender: "Male",
      description: "Dignified and crisp, with a dry wit",
      preview_url: null,
      source: "account",
      languages: ["English"],
      starred: false,
    },
    {
      voice_id: "voice-thomas",
      name: "Thomas",
      language: "English",
      accent: "British",
      country_code: "GB",
      gender: "Male",
      description: "Polished and measured, a natural presenter",
      preview_url: null,
      source: "account",
      languages: ["English"],
      starred: false,
    },
    {
      voice_id: "voice-amelie",
      name: "Amelie",
      language: "French",
      accent: "Canadian",
      country_code: "CA",
      gender: "Female",
      description: "Warm and bright, gently curious",
      preview_url: null,
      source: "account",
      languages: ["French", "English"],
      starred: true,
    },
    {
      voice_id: "voice-nikolai",
      name: "Nikolai",
      language: "Russian",
      accent: "Russian",
      country_code: "RU",
      gender: "Male",
      description: "Low and steady, an easy authority",
      preview_url: null,
      source: "account",
      languages: ["Russian"],
      starred: false,
    },
  ],
};

export const FEATURE_FLAGS = {
  features: [
    {
      key: "BROWSER_OBSCURA",
      label: "Obscura browser engine",
      description:
        "Run browser tasks on Obscura, a lighter self-hosted engine. It may break on some sites; when it does, GAIA falls back to Chrome.",
      stage: "experimental",
      enabled: false,
      available: true,
      unavailable_reason: null,
    },
    {
      key: "TASK_BOARD",
      label: "Task board",
      description:
        "Group tasks on a board with columns and drag-and-drop, instead of the flat list.",
      stage: "experimental",
      enabled: true,
      available: true,
      unavailable_reason: null,
    },
    {
      key: "VOICE_DUPLEx",
      label: "Voice cloning",
      description:
        "Clone your own voice and use it in voice mode. This experiment is paused for your region.",
      stage: "experimental",
      enabled: false,
      available: false,
      unavailable_reason: "Not available in your region yet.",
    },
  ],
};

/** Users whose public profile card the fixture seeds, for the real Mongo seed. */
export const seedPublicCard = async (cardId) => {
  const now = new Date(Date.parse(MAIL_NOW));
  const update = {
    $set: {
      "onboarding.house": "Bluehaven",
      "onboarding.personality_phrase": "Calm under pressure, curious by default",
      "onboarding.user_bio":
        "Building small tools that make the day lighter. Mostly coffee and long walks between meetings.",
      "onboarding.overlay_color": "rgba(0, 187, 255, 0.2)",
      "onboarding.overlay_opacity": 40,
      "onboarding.account_number": 42,
      "onboarding.member_since": now.toLocaleDateString("en-US", {
        month: "short",
        day: "2-digit",
        year: "numeric",
        timeZone: "UTC",
      }),
    },
  };
  // The API's database name depends on the stack's env (`gaia` in
  // apps/api/.env, `GAIA` on the shared dev stack). Write the card to whichever
  // one holds the minted user instead of guessing.
  const script = `
    for (const name of ["gaia", "GAIA"]) {
      const result = db.getSiblingDB(name).users.updateOne(
        { _id: ObjectId(${JSON.stringify(cardId)}) },
        ${JSON.stringify(update)}
      );
      if (result.matchedCount === 1) {
        print("public card seeded in " + name);
        quit(0);
      }
    }
    throw new Error("public card seed found no user " + ${JSON.stringify(cardId)});
  `;
  await execFileAsync("mongosh", [
    process.env.MONGODB_URI ?? "mongodb://localhost:27017",
    "--quiet",
    "--eval",
    script,
  ]);
};

/** Mint the dedicated public-card owner and return its id, stable across runs. */
export const mintProfileUser = async () => {
  const response = await fetch(`${API}/dev/users`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ email: PROFILE_USER, name: "Profile Fixture" }),
  });
  if (!response.ok) {
    throw new Error(
      `POST /dev/users failed (${response.status}); is the dev stack up with dev auth bypass?`,
    );
  }
  const user = await response.json();
  return user.id;
};

const json = (body, status = 200) => ({
  status,
  contentType: "application/json",
  body: JSON.stringify(body),
});

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const TRANSPARENT_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=",
  "base64",
);

/**
 * Install every fixture the case needs. Unknown endpoints fall through to the
 * real dev stack, so auth, the shell and unrelated widgets stay live.
 *
 * The web dev server may have booted against a different API port than the
 * worktree's (or none at all), so mismatched API origins are rewritten to
 * API_PORT first. Registering this first keeps every specific route below in
 * front of it, since Playwright runs handlers newest-first.
 */
export const installFixtures = async (page, fixture, options = {}) => {
  await page.route("**/api/v1/**", (route) => {
    const url = new URL(route.request().url());
    if (url.port === String(API_PORT)) return route.fallback();
    url.port = String(API_PORT);
    return route.continue({ url: url.href });
  });
  // The dev user is shared with the rest of the stack (another agent's e2e
  // reset deletes and recreates it), so the shell cannot depend on it.
  await page.route("**/api/v1/user/me", (route) =>
    route.fulfill(json(PAYMENT_USER)),
  );
  if (fixture === "sparkles") {
    await page.route("https://assets.codepen.io/**/sparkles.gif", (route) =>
      route.fulfill({ status: 200, contentType: "image/gif", body: TRANSPARENT_PNG }),
    );
  }
  if (fixture === "flags") {
    await page.route("https://flagcdn.com/**", (route) =>
      route.fulfill({ status: 200, contentType: "image/png", body: TRANSPARENT_PNG }),
    );
  }
  if (fixture === "mail") {
    await page.route("**/api/v1/gmail/**", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname.replace(/^\/api\/v1/, "");

      if (path === "/gmail/messages") {
        return route.fulfill(
          json(
            url.searchParams.get("pageToken") === "fixture-page-2"
              ? MAIL_SECOND_PAGE
              : MAIL_FIRST_PAGE,
          ),
        );
      }
      if (path === "/gmail/importance-summaries/bulk") {
        return route.fulfill(json({ emails: {} }));
      }
      if (path.startsWith("/gmail/thread/")) {
        const threadId = decodeURIComponent(path.slice("/gmail/thread/".length));
        return route.fulfill(json({ thread: { messages: MAIL_THREADS[threadId] ?? [] } }));
      }
      if (path.startsWith("/gmail/message/")) {
        const id = decodeURIComponent(path.slice("/gmail/message/".length));
        const message = [...MAIL_PAGE_1, ...MAIL_PAGE_2].find((entry) => entry.id === id);
        return route.fulfill(json({ message: message ?? null, status: "success" }));
      }
      return route.fulfill(json({ success: true, status: "success" }));
    });
  }
  if (fixture === "payment") {
    const verification = fixturePaymentVerification(options.paymentState);
    await page.route("**/api/v1/payments/**", async (route) => {
      const path = new URL(route.request().url()).pathname.replace(/^\/api\/v1/, "");
      if (path === "/payments/verify-payment") return verification(route);
      if (path === "/payments/plans") return route.fulfill(json([PAYMENT_PLAN]));
      if (path === "/payments/subscription-status") {
        return route.fulfill(json(PAYMENT_SUBSCRIPTION));
      }
      return route.fulfill(json({}));
    });
    await page.route("**/api/v1/user/me", (route) => route.fulfill(json(PAYMENT_USER)));
  }
  if (fixture === "settings") {
    await page.route("**/api/v1/user/me", (route) =>
      route.fulfill(json({ ...PAYMENT_USER, role: "admin" })),
    );
    await page.route("**/api/v1/members", (route) => {
      if (route.request().method() === "GET") {
        return route.fulfill(json(MEMBERS_OVERVIEW));
      }
      return route.fulfill(json({}));
    });
    await page.route("**/api/v1/members/**", (route) => route.fulfill(json({})));
    await page.route("**/api/v1/voice/voices", (route) => {
      if (route.request().method() === "GET") return route.fulfill(json(VOICES));
      return route.fulfill(json({ success: true }));
    });
    await page.route("**/api/v1/features", (route) => {
      if (route.request().method() === "GET") {
        return route.fulfill(json(FEATURE_FLAGS));
      }
      return route.fulfill(json(FEATURE_FLAGS.features[0]));
    });
    await page.route("https://flagcdn.com/**", (route) =>
      route.fulfill({ status: 200, contentType: "image/png", body: TRANSPARENT_PNG }),
    );
  }
};

/** Which verify-payment answer this run uses: success, error, or a held spinner. */
export const fixturePaymentVerification = (state = "success") => {
  return async (route) => {
    if (state === "success") {
      return route.fulfill(json({ payment_completed: true }));
    }
    if (state === "error") {
      return route.fulfill(json({ payment_completed: false }));
    }
    // "verifying": hold the answer so the spinner state is captured.
    await sleep(120_000).catch(() => undefined);
    return route.fulfill(json({ payment_completed: true })).catch(() => undefined);
  };
};
