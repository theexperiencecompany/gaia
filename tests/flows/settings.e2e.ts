import { test } from "@e2e-dev/web";
import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";

const FLAG = "BROWSER_OBSCURA";
const FLAG_SWITCH = /Obscura browser engine/;

interface FeatureFlag {
  key: string;
  enabled: boolean;
}

/**
 * Start from the flag off and restore whatever this run found, so the test
 * owns its arrange state without leaving the shared dev user changed.
 */
const withRestoredFlag = test.extend<{ restoredFlag: undefined }>({
  restoredFlag: [
    async ({ request }, use) => {
      const list = await request.get(apiUrl("/api/v1/features"));
      if (list.status < 200 || list.status >= 300) {
        throw new Error(
          `feature list failed: ${list.status} ${await list.text()}`,
        );
      }
      const { features } = (await list.json()) as { features: FeatureFlag[] };
      const original = features.find(
        (feature) => feature.key === FLAG,
      )?.enabled;
      if (original === undefined) {
        throw new Error(
          `${FLAG} is not a user-togglable feature on this stack`,
        );
      }

      const off = await request.patch(apiUrl(`/api/v1/features/${FLAG}`), {
        json: { enabled: false },
      });
      if (off.status < 200 || off.status >= 300) {
        throw new Error(
          `feature reset failed: ${off.status} ${await off.text()}`,
        );
      }

      let cleanupError: Error | undefined;
      try {
        await use(undefined);
      } finally {
        try {
          const restored = await request.patch(
            apiUrl(`/api/v1/features/${FLAG}`),
            { json: { enabled: original } },
          );
          if (restored.status < 200 || restored.status >= 300) {
            cleanupError = new Error(
              `feature restore failed: ${restored.status} ${await restored.text()}`,
            );
          }
        } catch (error) {
          cleanupError =
            error instanceof Error ? error : new Error(String(error));
        }
      }
      if (cleanupError) throw cleanupError;
    },
    { auto: true },
  ],
});

test.describe("settings", () => {
  withRestoredFlag(
    "keeps an experimental feature enabled after a reload",
    async ({ app, browser, screen }) => {
      await app.open("/settings/experimental");
      const offSwitch = screen.getByRole("switch", FLAG_SWITCH, {
        checked: false,
      });
      await offSwitch.waitFor();

      await offSwitch.tap();
      // Disabled while saving, so this also waits for the PATCH to settle.
      await screen
        .getByRole("switch", FLAG_SWITCH, { checked: true, disabled: false })
        .waitFor();

      await browser.reload();

      await expect(screen.getByRole("switch", FLAG_SWITCH)).toBeChecked();
    },
  );
});
