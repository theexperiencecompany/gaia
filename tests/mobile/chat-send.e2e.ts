import {
  createQrCode,
  describe,
  expect,
  qrDeepLink,
  signIn,
  test,
  unreadChats,
} from "./support/fixtures";

describe("Sending a chat message", () => {
  test("sends a message, streams the reply, renders its tool card, and keeps the thread when the drawer closes", async ({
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
    await screen.getByTestId("qr-login-screen-confirm").tap();
    await expect(screen.getByTestId("chat-screen")).toBeVisible();

    const message =
      '[[tool:create_todo {"title":"Book flights to Tokyo"}]] [[say:Added that to your tasks.]]';
    const input = screen.getByTestId("composer-input");
    await input.tap();
    await input.fill(message);
    await screen.getByTestId("composer-send-button").tap();

    await expect(screen.getByText("Added that to your tasks.")).toBeVisible();
    await expect(
      screen.getByText("Book flights to Tokyo").first(),
    ).toBeVisible();

    // Open the history drawer and close it by tapping the dimmed strip to the right of the panel.
    await screen.getByTestId("chat-menu-button").tap();
    await expect(screen.getByTestId("sidebar-chats")).toBeVisible();
    const { width, height } = await device.viewport();
    await screen.tapAt({ x: width - 10, y: height / 2 });
    await expect(screen.getByText("Added that to your tasks.")).toBeVisible();

    // The conversation is now in the account's history.
    await screen.getByTestId("chat-menu-button").tap();
    await expect(screen.getByTestId("sidebar-chats")).toBeVisible();
    await expect(
      screen.getByText("Sample conversation 1", { exact: false }),
    ).toBeVisible();
  });

  // Unread is what rings the phone, so a reply must be unread while nobody sees it and read once somebody does.
  test("a reply that lands while the app is closed is unread until its chat is opened", async ({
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
    await signIn(device, screen, await createQrCode(request, account));
    expect(await unreadChats(request, account)).toEqual([]);

    const input = screen.getByTestId("composer-input");
    await input.tap();
    // Held back, so the reply lands after the app is closed.
    await input.fill("[[wait:8000]][[say:Your flight is on time.]]");
    await screen.getByTestId("composer-send-button").tap();
    await expect(input).toHaveValue("");
    await device.closeApp();

    await expect
      .poll(async () => (await unreadChats(request, account)).length, {
        timeout: 30_000,
      })
      .toBe(1);
    const [title] = await unreadChats(request, account);

    await app.open();
    await screen.getByTestId("chat-menu-button").tap();
    await screen.getByText(title, { exact: false }).first().tap();
    await expect(screen.getByText("Your flight is on time.")).toBeVisible();
    await expect.poll(() => unreadChats(request, account)).toEqual([]);
  });
});
