import {
  createQrCode,
  describe,
  expect,
  qrDeepLink,
  test,
} from "./support/fixtures";

describe("Choosing a tool", () => {
  // Release risk: the picker is the composer's only way to tools, and its choice must reach the server.
  test("finds a tool by search, puts it on the message and keeps it once sent", async ({
    account,
    app,
    device,
    request,
    screen,
  }) => {
    await device.clearKeychain();
    await app.clearState();
    await app.open();
    await expect(screen.getByTestId("apple-sign-in-button")).toBeVisible();
    const code = await createQrCode(request, account);
    await device.openLink(qrDeepLink(code));
    await screen
      .getByRole("button", "Open")
      .tap({ timeout: 2_000 })
      .catch(() => undefined);
    await screen.getByTestId("qr-login-screen-confirm").tap();
    await expect(screen.getByTestId("chat-screen")).toBeVisible();

    await screen.getByTestId("composer-tools-button").tap();
    await screen.getByTestId("tool-picker-search").fill("create reminder");
    await screen.getByText("Create Reminder").first().tap();
    await expect(
      screen.getByRole("button", "Remove Create Reminder"),
    ).toBeVisible();

    await screen.getByTestId("composer-input").fill("[[say:On it.]]");
    await screen.getByTestId("composer-send-button").tap();
    await expect(screen.getByText("On it.", { exact: true })).toBeVisible();

    // Off the next message, and still on the one it was sent with.
    await expect(
      screen.getByRole("button", "Remove Create Reminder"),
    ).toHaveCount(0);
    await expect(screen.getByText("Create Reminder")).toBeVisible();
  });
});
