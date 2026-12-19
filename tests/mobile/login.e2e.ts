import { describe, expect, test } from "./support/fixtures";

describe("Login", () => {
  test("shows Google sign-in and the QR hint on a fresh install", async ({
    app,
    device,
    screen,
  }) => {
    await device.setAppearance("dark");
    await device.clearKeychain();
    await app.clearState();
    await app.open();

    await expect(screen.getByTestId("login-screen")).toBeVisible();
    await expect(screen.getByTestId("login-wordmark")).toBeVisible();
    await expect(screen.getByTestId("login-qr-scan-button")).toBeVisible();
    await expect(screen.getByTestId("google-sign-in-button")).toBeVisible();
    await expect(screen.getByText("Continue with Google")).toBeVisible();
    await expect(
      screen.getByText("Sign in from your computer", { exact: false }),
    ).toBeVisible();
    await expect(screen.getByText("Cloud · api.heygaia.io")).toBeHidden();

    // The QR card opens the in-app scanner; back returns to login.
    await screen.getByTestId("login-qr-scan-button").tap();
    await expect(screen.getByTestId("qr-scanner-screen")).toBeVisible();
    await expect(screen.getByTestId("qr-scanner-back")).toBeVisible();
    await screen.getByTestId("qr-scanner-back").tap();
    await expect(screen.getByTestId("login-screen")).toBeVisible();
  });
});
