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
    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();

    const code = await createQrCode(request, account);
    await device.openLink(qrDeepLink(code));
    // iOS may ask "Open in “Gaia”?" when a custom scheme opens from outside the app.
    await screen
      .getByRole("button", "Open")
      .tap({ timeout: 2_000 })
      .catch(() => undefined);

    // Any page or message can open this link, so the phone asks before it signs in.
    await expect(screen.getByTestId("chat-screen")).not.toBeVisible();
    await screen.getByTestId("qr-login-screen-confirm").tap();
    await expect(screen.getByTestId("chat-screen")).toBeVisible();
    await expect(screen.getByTestId("new-chat-hero")).toBeVisible();

    await screen.getByTestId("chat-menu-button").tap();
    await expect(screen.getByTestId("sidebar-chats")).toBeVisible();
    const seeded = screen.getByText("Sample conversation 1", {
      exact: false,
    });
    await expect(seeded).toBeVisible();

    await seeded.tap();
    await expect(screen.getByTestId("chat-thread-list")).toBeVisible();
  });

  test("a link to someone else's server names it", async ({
    app,
    device,
    screen,
  }) => {
    await device.setAppearance("dark");
    await device.clearKeychain();
    await app.clearState();
    await app.open();
    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();

    await device.openLink(qrDeepLink("any-code", "https://gaia.example.com"));
    await screen
      .getByRole("button", "Open")
      .tap({ timeout: 2_000 })
      .catch(() => undefined);
    await expect(screen.getByTestId("qr-login-screen-message")).toContainText(
      "https://gaia.example.com",
    );
  });

  test("saying no leaves the phone signed out and the code unused", async ({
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
    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();

    const link = qrDeepLink(await createQrCode(request, account));
    const openLink = async () => {
      await device.openLink(link);
      await screen
        .getByRole("button", "Open")
        .tap({ timeout: 2_000 })
        .catch(() => undefined);
    };
    await openLink();
    await screen.getByTestId("qr-login-screen-back").tap();
    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();

    await openLink();
    await screen.getByTestId("qr-login-screen-confirm").tap();
    await expect(screen.getByTestId("chat-screen")).toBeVisible();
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
    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();

    await device.openLink(qrDeepLink("not-a-real-code"));
    await screen
      .getByRole("button", "Open")
      .tap({ timeout: 2_000 })
      .catch(() => undefined);
    await screen.getByTestId("qr-login-screen-confirm").tap();
    await expect(screen.getByTestId("qr-login-screen-message")).toContainText(
      "expired or was already used",
    );

    await screen.getByTestId("qr-login-screen-back").tap();
    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();
  });
});
