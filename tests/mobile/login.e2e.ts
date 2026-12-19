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
    await expect(screen.getByTestId("google-sign-in-button")).toBeVisible();
    await expect(screen.getByText("Continue with Google")).toBeVisible();
    await expect(screen.getByText("Sign in from your computer")).toBeVisible();
    await expect(screen.getByTestId("login-qr-hint")).toContainText(
      "Connect phone",
    );
    await expect(screen.getByText("Cloud · api.heygaia.io")).toBeHidden();
  });
});
