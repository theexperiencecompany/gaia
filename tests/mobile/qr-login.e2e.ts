import {
  createQrCode,
  describe,
  expect,
  qrDeepLink,
  test,
} from "./support/fixtures";

describe("QR login from web chat", () => {
  test("scanning a fresh QR signs in and lists the account's chats", async ({
    account,
    app,
    device,
    request,
    screen,
  }) => {
    await device.setAppearance("dark");
    await device.clearKeychain();
    await app.clearState();
    await app.open();
    await expect(screen.getByTestId("login-wordmark")).toBeVisible();

    const code = await createQrCode(request, account);
    await device.openLink(qrDeepLink(code));
    // iOS may ask "Open in “Gaia”?" when a custom scheme opens from outside the app.
    await screen
      .getByRole("button", "Open")
      .tap({ timeout: 2_000 })
      .catch(() => undefined);

    await expect(screen.getByTestId("chat-screen")).toBeVisible();
    await expect(screen.getByTestId("new-chat-hero")).toBeVisible();

    await screen.getByTestId("chat-menu-button").tap();
    await expect(screen.getByTestId("sidebar-chats")).toBeVisible();
    const seeded = screen.getByText("Sample conversation 1", {
      exact: false,
    });
    await expect(seeded).toBeVisible();

    await seeded.tap();
    await expect(screen.getByTestId("chat-title")).toContainText(
      "Sample conversation 1",
    );
  });

  test("a used or unknown QR code explains the failure and returns to login", async ({
    app,
    device,
    screen,
  }) => {
    await device.setAppearance("dark");
    await device.clearKeychain();
    await app.clearState();
    await app.open();
    await expect(screen.getByTestId("login-wordmark")).toBeVisible();

    await device.openLink(qrDeepLink("not-a-real-code"));
    await screen
      .getByRole("button", "Open")
      .tap({ timeout: 2_000 })
      .catch(() => undefined);
    await expect(screen.getByTestId("qr-login-screen")).toBeVisible();
    await expect(screen.getByTestId("qr-login-screen-message")).toContainText(
      "expired or was already used",
    );

    await screen.getByTestId("qr-login-screen-back").tap();
    await expect(screen.getByTestId("login-wordmark")).toBeVisible();
  });
});
