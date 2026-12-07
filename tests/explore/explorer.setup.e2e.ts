import { test } from "@e2e-dev/web";
import { expect } from "e2e";
import { EXPLORER_EMAIL, EXPLORER_SESSION } from "../support/explorer";
import { signInFreshAccount } from "../support/fixtures";
import { apiUrl } from "../support/flows/api";
import { COMPOSER_PLACEHOLDER } from "../support/harness";

test.setup(
  "sign in as the explorer",
  { sessions: [EXPLORER_SESSION] },
  async ({ app, browser, request, screen, session }) => {
    const previous = await request.delete(
      apiUrl(`/api/v1/dev/users/${encodeURIComponent(EXPLORER_EMAIL)}`),
    );
    expect([200, 404]).toContain(previous.status);
    await signInFreshAccount(
      { app, browser, request },
      { stage: "pro", email: EXPLORER_EMAIL },
    );
    await app.open("/c");
    await screen
      .getByPlaceholder(COMPOSER_PLACEHOLDER, { exact: false })
      .waitFor();
    await session.save(EXPLORER_SESSION);
  },
);
