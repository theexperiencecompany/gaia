import { describe, expect, test } from "./support/fixtures";

describe("Login", () => {
  test("offers Apple, Google and a QR scan on a fresh install", async ({
    app,
    device,
    screen,
  }) => {
    await device.setAppearance("dark");
    await device.clearKeychain();
    await app.clearState();
    await app.open();

    await expect(screen.getByTestId("login-wordmark")).toBeVisible();
    await expect(screen.getByTestId("login-qr-scan-button")).toBeVisible();
    await expect(screen.getByTestId("google-sign-in-button")).toBeVisible();
    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();

    // The scan button opens the in-app scanner; back returns to login.
    await screen.getByTestId("login-qr-scan-button").tap();
    await expect(screen.getByTestId("qr-scanner-screen")).toBeVisible();
    await expect(screen.getByTestId("qr-scanner-back")).toBeVisible();
    await screen.getByTestId("qr-scanner-back").tap();
    await expect(screen.getByTestId("login-wordmark")).toBeVisible();
  });

  // Any app or page can open this link; it used to sign the phone in to whatever account it named.
  test("a provider link nobody here is waiting for asks before it signs in", async ({
    app,
    device,
    screen,
  }) => {
    await device.setAppearance("dark");
    await device.clearKeychain();
    await app.clearState();
    await app.open();
    await expect(screen.getByTestId("login-wordmark")).toBeVisible();

    await device.openLink("gaiamobile://auth/callback?token=someone-elses");
    await screen
      .getByRole("button", "Open")
      .tap({ timeout: 10_000 })
      .catch(() => undefined);

    await expect(
      screen.getByTestId("auth-callback-screen-confirm"),
    ).toBeVisible();
    await screen.getByTestId("auth-callback-screen-back").tap();
    await expect(screen.getByTestId("login-wordmark")).toBeVisible();
  });
});
