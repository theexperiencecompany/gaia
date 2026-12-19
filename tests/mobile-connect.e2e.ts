import { expect } from "e2e";
import { test } from "./support/fixtures";
import { apiBaseUrl, apiUrl } from "./support/flows/api";

test.describe("link mobile from settings", () => {
  test("shows a one-time QR modal in Settings and the landing page hands the code to the app", async ({
    account,
    app,
    request,
    screen,
  }) => {
    await app.open("/settings/mobile");

    // The tab opens with the QR already generated; closing leaves the Show QR button.
    await expect(screen.getByTestId("connect-phone-modal")).toBeVisible();
    await expect(screen.getByTestId("connect-phone-qr")).toBeVisible();
    await expect(screen.getByTestId("connect-phone-countdown")).toContainText(
      "Expires in",
    );

    await screen.getByTestId("connect-phone-close").tap();
    await expect(screen.getByTestId("connect-phone-modal")).toHaveCount(0);

    const trigger = screen.getByTestId("connect-phone-button");
    await trigger.waitFor();
    await trigger.tap();
    await expect(screen.getByTestId("connect-phone-modal")).toBeVisible();
    await expect(screen.getByTestId("connect-phone-qr")).toBeVisible();
    await screen.getByTestId("connect-phone-close").tap();
    await expect(screen.getByTestId("connect-phone-modal")).toHaveCount(0);

    // Mint a code like the modal does and open the page the QR points at.
    const created = await request.post(apiUrl("/api/v1/mobile-auth/qr"), {
      headers: account.headers,
    });
    expect(created.status).toBe(200);
    const { code } = await created.json<{ code: string; expires_in: number }>();
    const apiOrigin = apiBaseUrl();
    const query = `code=${encodeURIComponent(code)}&api=${encodeURIComponent(apiOrigin)}`;
    await app.open(`/connect-phone?${query}`);

    const openApp = screen.getByTestId("connect-phone-open-app");
    await expect(openApp).toBeVisible();
    await expect(openApp).toHaveAttribute(
      "href",
      `gaiamobile://auth/qr?${query}`,
    );
    await expect(
      screen.getByTestId("connect-phone-install-steps"),
    ).toBeVisible();
  });
});
