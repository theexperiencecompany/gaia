// This file configures the initialization of Sentry on the client.
// The added config here will be used whenever a users loads a page in their browser.
// https://docs.sentry.io/platforms/javascript/guides/nextjs/
//
// Both Sentry (~128KB) and PostHog (~47KB) are fully deferred via dynamic import
// so their chunks do not execute during the critical rendering path. Without
// deferral Sentry alone causes ~630ms of long tasks (TBT) at page load.

import { config as configureZod } from "zod/v4/core";
import { DODO_RETURN_IDENTIFYING_PARAMS } from "@/features/pricing/lib/dodoReturnUrl";
import { rememberEmailVisit, takeEmailVisit } from "@/lib/emailVisit";
import { onFirstInteraction } from "@/lib/firstInteraction";
import { whenIdle } from "@/lib/idle";
import {
  EXTENSION_URL_PATTERNS,
  filterExceptionBeforeSend,
  filterSentryEvent,
  IGNORED_EXCEPTION_MESSAGES,
} from "@/lib/observability/exception-filter";
import { redactRecapCode } from "@/lib/observability/recap-redaction";
// Type-only import — zero runtime cost.
import type * as SentryNs from "@/lib/observability/sentryClient";
import { takeSetupLinkToken } from "@/lib/setupLinkToken";

// The CSP allows no eval, so zod skips its new Function() probe instead of tripping a violation on every app page.
configureZod({ jitless: true });

// Holds the real Sentry function once the module loads at idle time.
let _captureRouterTransitionStart:
  | typeof SentryNs.captureRouterTransitionStart
  | null = null;

if (typeof window !== "undefined") {
  // Now, not at idle: /login leaves for the sign-in page before the browser is ever idle.
  rememberEmailVisit(window.location.search);
  takeSetupLinkToken();

  const loadObservability = async () => {
    // Sentry (production only)
    if (process.env.NODE_ENV === "production") {
      try {
        const Sentry = await import("@/lib/observability/sentryClient");

        Sentry.init({
          dsn: process.env.NEXT_PUBLIC_SENTRY_DSN,
          // Inlined at build time; must equal the release the maps upload under.
          release: process.env.NEXT_PUBLIC_SENTRY_RELEASE,

          // Replay integration is lazy-loaded below after init — ~100KB gzipped.
          integrations: [],

          tracesSampleRate: 1,
          enableLogs: true,
          replaysSessionSampleRate: 0.1,
          replaysOnErrorSampleRate: 1.0,
          debug: false,

          // Drop noise from crawlers, extensions, and third-party scripts on SEO
          // pages: `ignoreErrors`/`denyUrls` handle benign messages and extension
          // URLs; `beforeSend` enforces the bundle-frame allowlist those can't express, matching PostHog's `before_send`.
          ignoreErrors: [...IGNORED_EXCEPTION_MESSAGES],
          denyUrls: [...EXTENSION_URL_PATTERNS],
          beforeSend: filterSentryEvent,
        });

        _captureRouterTransitionStart = Sentry.captureRouterTransitionStart;

        // Session Replay is heavy (~100KB, ~760ms exec) with no value before
        // engagement — it dominated TBT on content pages, so defer to first
        // interaction; error replay still works for any session a user participates in.
        const loadReplay = () => {
          Sentry.lazyLoadIntegration("replayIntegration")
            .then((replayIntegration) => {
              // rrweb's initial snapshot reads layout across the document (~20
              // forced layouts). Wait past the initial interaction burst before
              // attaching at idle so it never stalls the user's first typing.
              globalThis.setTimeout(() => {
                whenIdle(
                  () => {
                    const client = Sentry.getClient();
                    if (client) client.addIntegration(replayIntegration());
                  },
                  { timeoutMs: 2500, fallbackDelayMs: 1000 },
                );
              }, 2000);
            })
            .catch(() => {
              // Replay is best-effort: a load failure must not break the page.
            });
        };
        onFirstInteraction(loadReplay);
      } catch {
        // Observability should never break the app.
      }
    }

    // PostHog (any environment where the project token is set). A missing
    // token is the normal local setup; in production it is an outage (web
    // analytics went dark for 25 days this way), so it is never silent there.
    const posthogProjectToken = process.env.NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN;
    if (!posthogProjectToken) {
      if (process.env.NODE_ENV === "production") {
        console.error(
          "NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN is unset in this production build: analytics is off",
        );
      }
      return;
    }

    try {
      const [{ default: posthog }, analytics] = await Promise.all([
        import("posthog-js"),
        import("@/lib/analytics"),
      ]);
      posthog.init(posthogProjectToken, {
        // Ingestion goes through the first-party /ingest proxy (see next.config.mjs
        // rewrites → NEXT_PUBLIC_POSTHOG_HOST) so ad blockers can't drop events;
        // ui_host resolves the toolbar/"view in PostHog" links to the configured region.
        api_host: "/ingest",
        ui_host: process.env.NEXT_PUBLIC_POSTHOG_HOST,
        defaults: "2025-05-24",
        capture_exceptions: true,
        debug: process.env.NODE_ENV === "development",
        // Session replay must be opted into in code — without an explicit
        // `session_recording` block the SDK sends events but no `$snapshot`
        // data, leaving Replay/Sessions empty.
        session_recording: {},
        // A Dodo return URL carries the customer's email and payment ids; the
        // SDK masks them at the source, so no event, person property or flags
        // request sends them. Also masks ad click ids (gclid etc.), barely used.
        mask_personal_data_properties: true,
        custom_personal_data_properties: [...DODO_RETURN_IDENTIFYING_PARAMS],
        // Drop the exception noise Sentry filters above, then strip a recap link's code.
        before_send: [filterExceptionBeforeSend, redactRecapCode],
      });

      // Synchronously, before posthog's next-tick initial pageview can carry a
      // legacy email id; then everything buffered while init waited replays in order.
      analytics.connectPostHog(posthog);
      const emailVisit = takeEmailVisit();
      if (emailVisit) analytics.track("platform_email:visited", emailVisit);
    } catch {
      // Analytics should never break the app.
    }
  };

  whenIdle(loadObservability, { timeoutMs: 4000, fallbackDelayMs: 3000 });
}

// Next.js calls this hook at the start of every client-side navigation.
// Transitions before Sentry loads go untracked — an acceptable tradeoff for
// eliminating ~630ms of TBT from the landing page.
export const onRouterTransitionStart: typeof SentryNs.captureRouterTransitionStart =
  (...args) => _captureRouterTransitionStart?.(...args);
